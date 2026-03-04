#!/bin/bash
# 用户反馈数据管理脚本

ACTION=${1:-"help"}

case $ACTION in
    "view")
        echo "📋 查看用户反馈数据..."
        if [ -f "feedback/user_feedback.json" ]; then
            cat feedback/user_feedback.json | jq '.'
        else
            echo "❌ 未找到反馈数据文件"
        fi
        ;;
    
    "export")
        EXPORT_FILE="feedback_backup_$(date +%Y%m%d_%H%M%S).json"
        if [ -f "feedback/user_feedback.json" ]; then
            cp feedback/user_feedback.json "$EXPORT_FILE"
            echo "✅ 反馈数据已导出到: $EXPORT_FILE"
        else
            echo "❌ 未找到反馈数据文件"
        fi
        ;;
    
    "docker-view")
        echo "📋 查看容器中的用户反馈..."
        docker compose exec axis-pia-assistant cat /app/feedback/user_feedback.json | jq '.'
        ;;
    
    "docker-export")
        echo "📤 从容器导出反馈数据..."
        EXPORT_FILE="feedback_backup_$(date +%Y%m%d_%H%M%S).json"
        docker compose cp axis-pia-assistant:/app/feedback/user_feedback.json "$EXPORT_FILE"
        echo "✅ 反馈数据已导出到: $EXPORT_FILE"
        ;;
    
    "stats")
        echo "📊 反馈统计..."
        if [ -f "feedback/user_feedback.json" ]; then
            TOTAL=$(cat feedback/user_feedback.json | jq 'length')
            POSITIVE=$(cat feedback/user_feedback.json | jq '[.[] | select(.rating == "positive")] | length')
            NEGATIVE=$(cat feedback/user_feedback.json | jq '[.[] | select(.rating == "negative")] | length')
            
            echo "总反馈数: $TOTAL"
            echo "👍 正面: $POSITIVE"
            echo "👎 负面: $NEGATIVE"
        else
            echo "❌ 未找到反馈数据文件"
        fi
        ;;
    
    "help"|*)
        echo "用户反馈数据管理工具"
        echo "====================="
        echo ""
        echo "用法: ./manage-feedback.sh [命令]"
        echo ""
        echo "命令:"
        echo "  view          - 查看反馈数据（需要jq）"
        echo "  export        - 导出反馈数据备份"
        echo "  docker-view   - 查看容器中的反馈数据"
        echo "  docker-export - 从容器导出反馈数据"
        echo "  stats         - 显示反馈统计（需要jq）"
        echo "  help          - 显示此帮助信息"
        echo ""
        echo "反馈数据位置:"
        echo "  本地: ./feedback/user_feedback.json"
        echo "  容器: /app/feedback/user_feedback.json"
        ;;
esac
